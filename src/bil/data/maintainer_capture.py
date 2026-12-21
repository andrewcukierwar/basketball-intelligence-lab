"""Guarded, resumable request-list capture for maintainer-run NBA Stats pulls (ADR-0051).

ADR-0051 lets agents write and offline-test collectors for official NBA Stats tables, but only
the maintainer may run them: agents never send requests to NBA hosts. This module holds the
parts every such collector shares, so each table module only has to declare its requests and
a payload validator:

* :func:`guard` refuses to run unless ``BIL_MAINTAINER_CAPTURE=1`` is set **and** the CLI got
  ``--confirm-maintainer-run``;
* :func:`run_capture` fetches each pending request through the ADR-0051
  :class:`~bil.data.local_capture.PoliteClient` (host allow-list, spacing, retry with backoff),
  stores the exact bytes by SHA-256 (mode 0444, kept even when validation fails, as evidence)
  and appends one line per attempt to ``captures/<UTC>/observations.jsonl``. ``manifest.json``
  follows when the run stops, including when it raises;
* :func:`first_valid_observations` is what the offline builds read.

Runs are resumable. A request key with a valid observation in any earlier run is skipped.
Keys never attempted go before earlier failures, so a block of permanently failing requests
cannot stall the queue at the consecutive-failure stop. A retry is a new, later observation,
never a back-dated one. Each observation carries ``observed_utc`` (stamped before the request)
and ``received_utc`` (stamped once the bytes are in hand); strict as-of clocks use the latter.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from bil.data.local_capture import (
    PayloadValidator,
    PoliteClient,
    _fetch_and_store,
    _iso_utc,
    _utc_stamp,
)

REQUIRED_ENV = "BIL_MAINTAINER_CAPTURE"
# Observation fields the capture itself writes; request metadata may not overwrite them.
RESERVED_FIELDS = frozenset(
    {
        "key",
        "url",
        "observed_utc",
        "received_utc",
        "ok",
        "status",
        "error",
        "sha256",
        "bytes",
        "object_relpath",
        "created_new_object",
        "not_modified",
    }
)
DEFAULT_MAX_CONSECUTIVE_FAILURES = 5
MIN_POLITE_INTERVAL = 1.0


class MaintainerCaptureError(RuntimeError):
    """Raised when a request list or store invariant is violated."""


@dataclass(frozen=True)
class CaptureRequest:
    """One request: a stable key, its URL, metadata copied into the log and a validator."""

    key: str
    url: str
    validator: PayloadValidator
    meta: Mapping[str, Any] = field(default_factory=dict)


def guard(env: Mapping[str, str], confirmed: bool, *, what: str, hosts: str = "NBA hosts") -> None:
    """Refuse agent-side execution: the env flag and the CLI flag are both required.

    ``hosts`` names the hosts the capture contacts, for the refusal message.
    """
    if not confirmed or env.get(REQUIRED_ENV) != "1":
        raise SystemExit(
            f"Refusing to run: the {what} capture is maintainer-run under ADR-0051. "
            f"Set {REQUIRED_ENV}=1 and pass --confirm-maintainer-run on the maintainer's "
            f"machine. Agents must not send requests to {hosts}."
        )


def check_interval(min_interval: float) -> None:
    if min_interval < MIN_POLITE_INTERVAL:
        raise SystemExit(f"--min-interval below {MIN_POLITE_INTERVAL:g} second is not polite")


def iter_observations(store: Path) -> Iterator[dict[str, Any]]:
    """Every attempt line from every run, in run order."""
    captures = store / "captures"
    if not captures.exists():
        return
    for log in sorted(captures.glob("*/observations.jsonl")):
        with log.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    yield json.loads(line)


def first_valid_observations(store: Path) -> dict[str, dict[str, Any]]:
    """Request key -> first valid observation across all runs."""
    first: dict[str, dict[str, Any]] = {}
    for obs in iter_observations(store):
        if obs.get("ok"):
            first.setdefault(str(obs["key"]), obs)
    return first


def run_capture(
    store: Path,
    requests: Sequence[CaptureRequest],
    *,
    client: PoliteClient,
    version: str,
    attribution: str,
    max_requests: int,
    confirmed: bool,
    env: Mapping[str, str] | None = None,
    max_consecutive_failures: int = DEFAULT_MAX_CONSECUTIVE_FAILURES,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    log: TextIO | None = None,
) -> dict[str, Any]:
    """Fetch every pending request politely and record each attempt.

    Applies :func:`guard` itself (``env`` defaults to the process environment), so a
    programmatic caller cannot skip it. Stops after ``max_requests`` attempts or
    ``max_consecutive_failures`` failures in a row (a block or outage should end the run, not
    be hammered).
    """
    hosts = sorted({urlparse(r.url).hostname or "?" for r in requests})
    guard(
        os.environ if env is None else env,
        confirmed,
        what=version,
        hosts=", ".join(hosts) if hosts else "NBA hosts",
    )
    keys = [r.key for r in requests]
    if len(set(keys)) != len(keys):
        raise MaintainerCaptureError("duplicate request keys")
    for request in requests:
        clash = RESERVED_FIELDS & set(request.meta)
        if clash:
            raise MaintainerCaptureError(f"{request.key}: metadata reuses {sorted(clash)}")
    done = first_valid_observations(store)
    tried = {str(o["key"]) for o in iter_observations(store)}
    pending = [r for r in requests if r.key not in done]
    pending.sort(key=lambda r: r.key in tried)  # stable: never-attempted first
    started = now_fn()
    run_dir = store / "captures" / _utc_stamp(started)
    if run_dir.exists():
        raise MaintainerCaptureError(f"run directory already exists: {run_dir}")
    run_dir.mkdir(parents=True)
    counts = {"attempted": 0, "ok": 0, "failed": 0}
    stop_reason = "complete"
    consecutive = 0
    try:
        with (run_dir / "observations.jsonl").open("a", encoding="utf-8") as obs_log:
            for request in pending:
                if counts["attempted"] >= max_requests:
                    stop_reason = "max_requests"
                    break
                entry, _ = _fetch_and_store(
                    store,
                    client,
                    {},
                    key=request.key,
                    url=request.url,
                    now_fn=now_fn,
                    use_cache=False,
                    validator=request.validator,
                )
                entry.update(dict(request.meta))
                entry["received_utc"] = _iso_utc(now_fn())
                obs_log.write(json.dumps(entry, sort_keys=True) + "\n")
                obs_log.flush()
                counts["attempted"] += 1
                if entry["ok"]:
                    counts["ok"] += 1
                    consecutive = 0
                else:
                    counts["failed"] += 1
                    consecutive += 1
                    if log is not None:
                        print(f"FAIL {request.key}: {entry.get('error')}", file=log)
                    if consecutive >= max_consecutive_failures:
                        stop_reason = "consecutive_failures"
                        break
                if log is not None and counts["attempted"] % 50 == 0:
                    print(f"{counts} of {len(pending)} pending", file=log)
    except BaseException as exc:
        stop_reason = f"error: {type(exc).__name__}: {exc}"
        raise
    finally:
        manifest = {
            "version": version,
            "attribution": attribution,
            "started_utc": _iso_utc(started),
            "finished_utc": _iso_utc(now_fn()),
            "requests": len(requests),
            "already_captured": len(requests) - len(pending),
            "pending_at_start": len(pending),
            "counts": counts,
            "stop_reason": stop_reason,
            "min_interval_seconds": client.min_interval,
            "max_requests": max_requests,
        }
        (run_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    return manifest


GITHUB_HOSTS = frozenset({"github.com", "objects.githubusercontent.com"})
GITHUB_HOST_SUFFIXES = (".githubusercontent.com",)


def github_host(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (
        host in GITHUB_HOSTS or any(host.endswith(s) for s in GITHUB_HOST_SUFFIXES)
    )


class _GitHubOnly(HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: Any, msg: Any, headers: Any, newurl: Any
    ) -> Request | None:
        if not github_host(str(newurl)):
            raise HTTPError(str(newurl), 403, "redirect off GitHub refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def github_fetch(url: str, *, user_agent: str, timeout: int = 300) -> bytes:
    """GET a public GitHub release asset, refusing any non-GitHub URL or redirect."""
    if not github_host(url):
        raise MaintainerCaptureError(f"not a GitHub URL: {url}")
    opener = build_opener(_GitHubOnly())
    with opener.open(Request(url, headers={"User-Agent": user_agent}), timeout=timeout) as resp:
        data: bytes = resp.read()
    return data


def parse_utc(text: str) -> datetime:
    """Parse a stored ``...Z`` or offset timestamp into an aware UTC datetime."""
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.utcoffset() is None:
        raise MaintainerCaptureError(f"timestamp without a timezone: {text!r}")
    return value.astimezone(UTC)
