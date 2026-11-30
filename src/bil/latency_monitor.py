"""Metadata-only source latency monitor (#255, approved by ADR-0048).

The monitor records **when** the corroboration and archive sources update, never **what** they
contain. Each run observes a fixed, registered list of targets and stores one immutable receipt
per UTC hour:

- **Bill Mill.** ``metadata.json`` (dataset names and update times only), plus ``HEAD`` requests
  on the current-season Parquet partitions (``Last-Modified``, ``ETag``, ``Content-Length``). The
  partition bodies are never requested.
- **Bill Mill workflow runs.** GitHub API run metadata for the ``update.yml`` workflow: start and
  update times, event and conclusion.
- **Bentes.** GitHub API release metadata for the ``pbp``, ``possessions`` and ``lineup_stats``
  tags: asset names, sizes, update times and digests. No asset is downloaded.
- **Shufinskiy.** GitHub API commit metadata for ``datasets/`` and the ``datasets`` tree on
  ``main``: file names, sizes and git blob digests. No archive is downloaded.

**Exposure guard.** A ``GET`` is allowed only for the registered metadata documents. Every data
file is observed with ``HEAD`` only. ``check_target`` enforces this before any request, and
``http_fetch`` refuses every redirect instead of following it, so no request reaches an
unchecked URL. Only allowlisted fields of a metadata document are kept: its body is digested,
never stored. So no value from an unexposed season (2026–27) is read or written.

**Receipts.** ``ROOT/receipts/<UTC date>/<UTC hour>Z/`` holds ``observations.json`` and
``manifest.json``. They are staged in a temporary directory and renamed into place, so a receipt
is complete or absent, and its files are then made read-only. Tamper detection is SHA-based
(the manifest records the observations digest). A rerun in the same hour validates the existing
receipt and reports ``unchanged``. Receipts are never rewritten.

**Report.** ``report`` reads every valid receipt and derives, per tracked item, each distinct
version with its first and last observation and its published hint. It depends only on the
receipts, so the same receipts always give the same report bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    OpenerDirector,
    Request,
    build_opener,
)

VERSION = "latency-monitor-issue-255-v1"
SCHEMA = 1
USER_AGENT = "Basketball-Intelligence-Lab/255 latency monitor (private noncommercial research)"
MAX_METADATA_BYTES = 4 * 1024 * 1024
TIMEOUT_S = 20
# The current (unexposed) season, by Bill Mill's end-year partition naming.
CURRENT_PARTITION = 2027

BILLMILL = "https://basketball-data.billmill.org/nba"
GITHUB_API = "https://api.github.com"
BILLMILL_TABLES = (
    "game_rotations",
    "team_game_logs",
    "player_game_logs",
    "game_events",
    "schedule",
)
BENTES_TAGS = ("pbp", "possessions", "lineup_stats")
# NBA hosts are never contacted (ADR-0048, robots.txt disallows Anthropic agents).
FORBIDDEN_HOSTS = ("nba.com", "nba.net", "nba.cloud")
METADATA_HOSTS = ("basketball-data.billmill.org", "api.github.com")

Method = Literal["GET", "HEAD"]
Kind = Literal["billmill_metadata", "partition_head", "workflow_runs", "release", "commits", "tree"]


@dataclass(frozen=True)
class Target:
    """One registered observation."""

    target_id: str
    url: str
    method: Method
    kind: Kind


@dataclass(frozen=True)
class Response:
    """What a fetch returns. ``body`` is empty for ``HEAD``."""

    status: int
    headers: Mapping[str, str]
    body: bytes = b""


Fetch = Callable[[Target], Response]


class MonitorError(ValueError):
    """A receipt or target violates the monitor's contract."""


class FetchRefused(MonitorError):
    """A response was refused (redirect or over-limit body); recorded as a failed observation."""


def targets(partition: int = CURRENT_PARTITION) -> tuple[Target, ...]:
    """The registered target list. Order is fixed so receipts are comparable."""
    items = [Target("billmill/metadata", f"{BILLMILL}/metadata.json", "GET", "billmill_metadata")]
    items += [
        Target(
            f"billmill/{table}/season={partition}",
            f"{BILLMILL}/stats/{table}/season={partition}/data.parquet",
            "HEAD",
            "partition_head",
        )
        for table in BILLMILL_TABLES
    ]
    items.append(
        Target(
            "billmill/workflow/update.yml",
            f"{GITHUB_API}/repos/llimllib/nba_data/actions/workflows/update.yml/runs?per_page=20",
            "GET",
            "workflow_runs",
        )
    )
    items += [
        Target(
            f"bentes/release/{tag}",
            f"{GITHUB_API}/repos/ramirobentes/nba_data/releases/tags/{tag}",
            "GET",
            "release",
        )
        for tag in BENTES_TAGS
    ]
    items.append(
        Target(
            "shufinskiy/commits/datasets",
            f"{GITHUB_API}/repos/shufinskiy/nba_data/commits?path=datasets&per_page=10",
            "GET",
            "commits",
        )
    )
    items.append(
        Target(
            "shufinskiy/tree/datasets",
            f"{GITHUB_API}/repos/shufinskiy/nba_data/git/trees/main:datasets",
            "GET",
            "tree",
        )
    )
    for target in items:
        check_target(target)
    return tuple(items)


BILLMILL_HOST = "basketball-data.billmill.org"
PARTITION_PATH = re.compile(r"/nba/stats/[a-z_]+/season=[0-9]{4}/data\.parquet")


def normalized_host(url: str) -> str:
    """Lower-case host without a trailing dot, so ``CDN.NBA.COM.`` matches ``nba.com``."""
    return (urlsplit(url).hostname or "").lower().rstrip(".")


def check_target(target: Target) -> None:
    """Refuse anything but metadata: GET only for metadata documents, HEAD for data files.

    It runs before any request is sent, and the fetch refuses every redirect
    (``NoRedirect``), so no request ever reaches a URL this function did not check.
    """
    parts = urlsplit(target.url)
    host = normalized_host(target.url)
    if parts.scheme != "https":
        raise MonitorError(f"{target.target_id}: only https is allowed")
    if any(host == h or host.endswith("." + h) for h in FORBIDDEN_HOSTS):
        raise MonitorError(f"{target.target_id}: NBA hosts are never contacted (ADR-0048)")
    segments = parts.path.split("/")
    if "%" in parts.path or any(segment in (".", "..") for segment in segments):
        raise MonitorError(f"{target.target_id}: dot segments and escapes are not allowed")
    if target.method == "HEAD":
        if (
            target.kind != "partition_head"
            or host != BILLMILL_HOST
            or parts.query
            or not PARTITION_PATH.fullmatch(parts.path)
        ):
            raise MonitorError(f"{target.target_id}: HEAD is only for Bill Mill data partitions")
        return
    if target.method != "GET" or host not in METADATA_HOSTS:
        raise MonitorError(f"{target.target_id}: GET is only for registered metadata hosts")
    if host == BILLMILL_HOST:
        if target.kind != "billmill_metadata" or parts.path != "/nba/metadata.json":
            raise MonitorError(f"{target.target_id}: only Bill Mill metadata.json may be read")
        return
    allowed = {
        "workflow_runs": re.compile(r"/repos/[\w.-]+/[\w.-]+/actions/workflows/[\w.-]+/runs"),
        "release": re.compile(r"/repos/[\w.-]+/[\w.-]+/releases/tags/[\w.-]+"),
        "commits": re.compile(r"/repos/[\w.-]+/[\w.-]+/commits"),
        "tree": re.compile(r"/repos/[\w.-]+/[\w.-]+/git/trees/[\w.:-]+(/[\w.:-]+)*"),
    }
    pattern = allowed.get(target.kind)
    if pattern is None or not pattern.fullmatch(parts.path):
        raise MonitorError(f"{target.target_id}: not a registered GitHub metadata endpoint")


# --- extraction: allowlisted metadata fields only -----------------------------------------


def _pick(record: Mapping[str, Any], fields: Sequence[str]) -> dict[str, Any]:
    return {field: record.get(field) for field in fields}


def extract(kind: Kind, payload: Any) -> Any:
    """Keep only names, update times, sizes and digests from a metadata document."""
    if kind == "billmill_metadata":
        datasets = payload.get("datasets", {}) if isinstance(payload, Mapping) else {}
        return {
            name: _pick(entry, ("source", "first_season", "last_season", "updated"))
            for name, entry in sorted(datasets.items())
            if isinstance(entry, Mapping)
        }
    if kind == "workflow_runs":
        runs = payload.get("workflow_runs", []) if isinstance(payload, Mapping) else []
        return sorted(
            (
                _pick(
                    run,
                    (
                        "id",
                        "event",
                        "status",
                        "conclusion",
                        "created_at",
                        "run_started_at",
                        "updated_at",
                        "head_sha",
                    ),
                )
                for run in runs
                if isinstance(run, Mapping)
            ),
            key=lambda run: str(run["id"]),
        )
    if kind == "release":
        assets = payload.get("assets", []) if isinstance(payload, Mapping) else []
        return {
            "tag": payload.get("tag_name") if isinstance(payload, Mapping) else None,
            "assets": sorted(
                (
                    _pick(asset, ("id", "name", "size", "created_at", "updated_at", "digest"))
                    for asset in assets
                    if isinstance(asset, Mapping)
                ),
                key=lambda asset: str(asset["name"]),
            ),
        }
    if kind == "commits":
        commits = payload if isinstance(payload, list) else []
        return [
            {
                "sha": commit.get("sha"),
                "committed_at": ((commit.get("commit") or {}).get("committer") or {}).get("date"),
                "message": (
                    str((commit.get("commit") or {}).get("message") or "").splitlines() or [""]
                )[0][:120],
            }
            for commit in commits
            if isinstance(commit, Mapping)
        ]
    if kind == "tree":
        entries = payload.get("tree", []) if isinstance(payload, Mapping) else []
        return {
            "truncated": payload.get("truncated") if isinstance(payload, Mapping) else None,
            "files": sorted(
                (
                    _pick(entry, ("path", "size", "sha"))
                    for entry in entries
                    if isinstance(entry, Mapping) and entry.get("type") == "blob"
                ),
                key=lambda entry: str(entry["path"]),
            ),
        }
    raise MonitorError(f"no extractor for {kind}")


HEADERS_KEPT = ("Last-Modified", "ETag", "Content-Length", "Content-Type")


def observe(target: Target, fetch: Fetch, clock: Callable[[], datetime]) -> dict[str, Any]:
    """One observation: status, kept headers, body digest and extracted metadata."""
    check_target(target)
    record: dict[str, Any] = {
        "target_id": target.target_id,
        "url": target.url,
        "method": target.method,
        "requested_at": clock().isoformat(),
    }
    try:
        response = fetch(target)
    except (HTTPError, URLError, OSError, TimeoutError, FetchRefused) as error:
        record.update(status=getattr(error, "code", None), error=type(error).__name__)
        return record
    lowered = {key.lower(): value for key, value in response.headers.items()}
    record["status"] = response.status
    record["headers"] = {
        name: lowered[name.lower()] for name in HEADERS_KEPT if name.lower() in lowered
    }
    if target.method == "HEAD":
        if response.body:
            raise MonitorError(f"{target.target_id}: a HEAD observation must carry no body")
        return record
    record["body_bytes"] = len(response.body)
    record["body_sha256"] = hashlib.sha256(response.body).hexdigest()
    if response.status == 200:
        try:
            payload = json.loads(response.body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            record["error"] = "invalid_json"
            return record
        try:
            record["metadata"] = extract(target.kind, payload)
        except (AttributeError, TypeError, KeyError, ValueError, IndexError):
            # An unexpected document shape fails this target only, not the receipt.
            record["error"] = "unexpected_metadata_shape"
    return record


class NoRedirect(HTTPRedirectHandler):
    """Refuse every redirect before a request is sent to its destination."""

    def redirect_request(
        self, req: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> Request | None:
        raise FetchRefused(f"redirect {code} to an unchecked URL refused: {newurl}")


def opener() -> OpenerDirector:
    """The production opener: default handlers, with redirects refused."""
    return build_opener(NoRedirect)


def http_fetch(target: Target, director: OpenerDirector | None = None) -> Response:
    """The production fetch: honest headers, no body for HEAD, bounded body for GET.

    The target is checked before the request is sent. Redirects are refused by ``NoRedirect``
    rather than followed, so no request goes to an unchecked URL.
    """
    check_target(target)
    headers = {"User-Agent": USER_AGENT}
    if normalized_host(target.url) == "api.github.com":
        headers["Accept"] = "application/vnd.github+json"
        headers["X-GitHub-Api-Version"] = "2022-11-28"
    request = Request(target.url, method=target.method, headers=headers)
    try:
        with (director or opener()).open(request, timeout=TIMEOUT_S) as response:
            if response.geturl() != target.url:
                raise FetchRefused(f"{target.target_id}: unexpected redirect")
            body = b""
            if target.method == "GET":
                body = response.read(MAX_METADATA_BYTES + 1)
                if len(body) > MAX_METADATA_BYTES:
                    raise FetchRefused(f"{target.target_id}: metadata document over limit")
            return Response(response.status, dict(response.headers.items()), body)
    except HTTPError as error:
        return Response(error.code, dict(error.headers.items()) if error.headers else {}, b"")


# --- receipts -------------------------------------------------------------------------------


def _dump(payload: Any) -> bytes:
    return (json.dumps(payload, indent=1, sort_keys=True) + "\n").encode("utf-8")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def slot_of(now: datetime) -> tuple[str, str]:
    """The UTC date and hour label of a run."""
    if now.utcoffset() is None:
        raise MonitorError("the run clock must be timezone-aware")
    utc = now.astimezone(UTC)
    return utc.date().isoformat(), f"{utc:%H}Z"


def receipt_dir(root: Path, now: datetime) -> Path:
    day, hour = slot_of(now)
    return root / "receipts" / day / hour


def validate_receipt(directory: Path) -> dict[str, Any]:
    """Check a receipt against its manifest and return the manifest."""
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    observations = (directory / "observations.json").read_bytes()
    if manifest.get("schema") != SCHEMA or _sha(observations) != manifest.get(
        "observations_sha256"
    ):
        raise MonitorError(f"receipt {directory} differs from its manifest")
    return dict(manifest)


def _fsync_tree(directory: Path) -> None:
    for path in directory.iterdir():
        with path.open("rb") as handle:
            os.fsync(handle.fileno())
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def capture(
    root: Path,
    now: datetime,
    fetch: Fetch = http_fetch,
    clock: Callable[[], datetime] | None = None,
    until: date | None = None,
    registered: Sequence[Target] | None = None,
) -> dict[str, Any]:
    """Observe every target once for this UTC hour. Idempotent and never overwrites.

    ``until`` is the last UTC date captured (inclusive). After it, a run returns
    ``outside_capture_window`` before any request and writes nothing. The launchd job keeps
    firing until it is booted out; those later runs are no-ops.

    The written receipt's files are made read-only (0400) and its directory 0500, owner only. Tamper
    detection is SHA-based: ``validate_receipt`` compares ``observations.json`` with the digest
    in ``manifest.json``. It detects an edited observations file, not a consistently rewritten
    pair.
    """
    day, hour = slot_of(now)
    if until is not None and now.astimezone(UTC).date() > until:
        return {"outcome": "outside_capture_window", "slot": f"{day}/{hour}"}
    target = receipt_dir(root, now)
    if target.is_dir():
        validate_receipt(target)
        return {"outcome": "unchanged", "slot": f"{day}/{hour}"}
    tick = clock or (lambda: datetime.now(UTC))
    items = tuple(registered) if registered is not None else targets()
    for item in items:
        check_target(item)
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".receipt-", dir=target.parent))
    try:
        started = tick().isoformat()
        observations = [observe(item, fetch, tick) for item in items]
        body = _dump(observations)
        (stage / "observations.json").write_bytes(body)
        manifest = {
            "schema": SCHEMA,
            "monitor_version": VERSION,
            "slot": f"{day}/{hour}",
            "started_at": started,
            "finished_at": tick().isoformat(),
            "targets": [item.target_id for item in items],
            "failures": sorted(
                o["target_id"]
                for o in observations
                if o.get("error") or o.get("status") not in (200,)
            ),
            "observations_sha256": _sha(body),
        }
        (stage / "manifest.json").write_bytes(_dump(manifest))
        for written in stage.iterdir():
            written.chmod(0o400)
        _fsync_tree(stage)
        try:
            stage.rename(target)
        except OSError:
            if not (target / "manifest.json").is_file():
                raise
            validate_receipt(target)
            return {"outcome": "unchanged", "slot": f"{day}/{hour}"}
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    target.chmod(0o500)
    saved = validate_receipt(target)
    return {
        "outcome": "captured",
        "slot": saved["slot"],
        "failures": saved["failures"],
        "observations_sha256": saved["observations_sha256"],
    }


# --- report ---------------------------------------------------------------------------------


def receipts(root: Path) -> list[tuple[str, dict[str, Any], list[dict[str, Any]]]]:
    """Every valid receipt in slot order. Invalid receipts are skipped and listed separately."""
    found: list[tuple[str, Path]] = []
    out: list[tuple[str, dict[str, Any], list[dict[str, Any]]]] = []
    base = root / "receipts"
    if not base.is_dir():
        return out
    for day in sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith(".")):
        for slot in sorted(p for p in day.iterdir() if p.is_dir() and not p.name.startswith(".")):
            found.append((f"{day.name}/{slot.name}", slot))
    for label, directory in found:
        try:
            manifest = validate_receipt(directory)
        except (OSError, ValueError, KeyError):
            out.append((label, {"invalid": True}, []))
            continue
        observations = json.loads((directory / "observations.json").read_text(encoding="utf-8"))
        out.append((label, manifest, observations))
    return out


def _http_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return parsedate_to_datetime(value).astimezone(UTC).isoformat()
    except (TypeError, ValueError):
        return None


def items_of(observation: Mapping[str, Any]) -> dict[str, tuple[Any, str | None]]:
    """Tracked items in one observation: ``item -> (identity, published hint)``."""
    if observation.get("status") != 200:
        return {}
    target = str(observation["target_id"])
    metadata = observation.get("metadata")
    headers = observation.get("headers", {})
    if observation.get("method") == "HEAD":
        identity = [
            headers.get("ETag"),
            headers.get("Last-Modified"),
            headers.get("Content-Length"),
        ]
        return {target: (identity, _http_date(headers.get("Last-Modified")))}
    if not isinstance(metadata, (dict, list)):
        return {}
    found: dict[str, tuple[Any, str | None]] = {}
    if target == "billmill/metadata" and isinstance(metadata, dict):
        for name, entry in metadata.items():
            found[f"{target}/{name}"] = (entry.get("updated"), entry.get("updated"))
    elif target.startswith("bentes/release/") and isinstance(metadata, dict):
        for asset in metadata.get("assets", []):
            found[f"{target}/{asset['name']}"] = (
                [asset.get("updated_at"), asset.get("size"), asset.get("digest")],
                asset.get("updated_at"),
            )
    elif target.startswith("shufinskiy/tree/") and isinstance(metadata, dict):
        for entry in metadata.get("files", []):
            found[f"{target}/{entry['path']}"] = ([entry.get("sha"), entry.get("size")], None)
    elif target.startswith("shufinskiy/commits/") and isinstance(metadata, list) and metadata:
        head = metadata[0]
        found[f"{target}/head"] = ([head.get("sha")], head.get("committed_at"))
    elif target.startswith("billmill/workflow/") and isinstance(metadata, list):
        for run in metadata:
            found[f"{target}/run/{run['id']}"] = (
                [run.get("status"), run.get("conclusion"), run.get("updated_at")],
                run.get("run_started_at") or run.get("created_at"),
            )
    return found


def _aware(value: Any) -> datetime | None:
    """An ISO timestamp with a timezone, or ``None`` for anything else (skipped, not raised)."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def _hours(later: str, earlier: str) -> float | None:
    end, start = _aware(later), _aware(earlier)
    if end is None or start is None:
        return None
    return round((end - start).total_seconds() / 3600, 3)


def report(root: Path) -> dict[str, Any]:
    """Version timelines per tracked item, derived from receipts only (deterministic)."""
    rows = receipts(root)
    invalid = [label for label, manifest, _ in rows if manifest.get("invalid")]
    timelines: dict[str, list[dict[str, Any]]] = defaultdict(list)
    failures: Counter[str] = Counter()
    slots = []
    for label, manifest, observations in rows:
        if manifest.get("invalid"):
            continue
        slots.append(label)
        for target_id in manifest.get("failures", []):
            failures[target_id] += 1
        for observation in observations:
            seen = str(observation.get("requested_at"))
            for item, (identity, hint) in items_of(observation).items():
                versions = timelines[item]
                if versions and versions[-1]["identity"] == identity:
                    versions[-1]["last_observed_at"] = seen
                    versions[-1]["observations"] += 1
                    continue
                versions.append(
                    {
                        "identity": identity,
                        "published_hint": hint,
                        "first_observed_at": seen,
                        "last_observed_at": seen,
                        "observations": 1,
                        "first_slot": label,
                    }
                )
    changes = []
    update_hours: dict[str, Counter[int]] = defaultdict(Counter)
    for item, versions in sorted(timelines.items()):
        for previous, version in zip(versions, versions[1:], strict=False):
            hint = version["published_hint"]
            changes.append(
                {
                    "item": item,
                    "published_hint": hint,
                    "first_observed_at": version["first_observed_at"],
                    "previous_last_observed_at": previous["last_observed_at"],
                    "observation_lag_h": _hours(version["first_observed_at"], hint),
                }
            )
            published = _aware(hint)
            if published is not None:  # a non-ISO or naive hint is kept but not binned
                family = item.split("/")[0] + "/" + item.split("/")[1]
                update_hours[family][published.astimezone(UTC).hour] += 1
    # NBA (not WNBA) archives of the unexposed season: the Stage R trigger, by name only.
    shufinskiy_2026 = sorted(
        name
        for name in (
            item.rsplit("/", 1)[1] for item in timelines if item.startswith("shufinskiy/tree/")
        )
        if re.fullmatch(r"(nbastatsv3|cdnnba|shotdetail)(_po)?_2026\.tar\.xz", name)
    )
    return {
        "monitor_version": VERSION,
        "receipts": len(slots),
        "first_slot": slots[0] if slots else None,
        "last_slot": slots[-1] if slots else None,
        "invalid_receipts": invalid,
        "target_failures": dict(sorted(failures.items())),
        "items_tracked": len(timelines),
        "changes": changes,
        "update_hours_utc": {
            family: {str(h): n for h, n in sorted(hours.items())}
            for family, hours in sorted(update_hours.items())
        },
        "shufinskiy_nba_2026_archives_seen": shufinskiy_2026,
        "current_season_items": {
            item: {
                "versions": len(versions),
                "latest_published_hint": versions[-1]["published_hint"],
                "latest_first_observed_at": versions[-1]["first_observed_at"],
            }
            for item, versions in sorted(timelines.items())
            if CURRENT_ITEM.search(item)
        },
    }


# Items about the current season's corroboration and box tables, summarized in the report.
CURRENT_ITEM = re.compile(
    rf"season={CURRENT_PARTITION}$|_{CURRENT_PARTITION}\.parquet$"
    rf"|^billmill/metadata/({'|'.join(BILLMILL_TABLES)})$"
)


def write_report(root: Path, out: Path) -> dict[str, Any]:
    payload = report(root)
    data = _dump(payload)
    out.write_bytes(data)
    return {"outcome": "reported", "receipts": payload["receipts"], "sha256": _sha(data)}


def main(argv: Iterable[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("capture")
    run.add_argument("--until", type=date.fromisoformat, help="last UTC date captured (inclusive)")
    summary = commands.add_parser("report")
    summary.add_argument("--out", type=Path, required=True)
    commands.add_parser("targets")
    args = parser.parse_args(list(argv) if argv is not None else None)
    os.umask(0o077)
    if args.command == "capture":
        result = capture(args.root, datetime.now(UTC), until=args.until)
    elif args.command == "report":
        result = write_report(args.root, args.out)
    else:
        result = {"targets": [vars(t) for t in targets()]}
    print(json.dumps(result, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
