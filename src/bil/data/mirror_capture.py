"""Immutable, content-addressed captures of the public GitHub mirrors (#256, ADR-0048).

One idempotent command stores, for the current season, the SportsDataverse tracking assets
(matchups, hustle, rim, offensive tracking and league dashboard) and ``nba_stats_rosters`` file, the release inventories that carry
asset IDs and publisher ``updated_at``, and the Shufinskiy ``datasets`` tree listing. Every
byte string is stored once under ``objects/<sha256[:2]>/<sha256>.<ext>`` and never rewritten.
Each run adds a receipt, ``captures/<UTC timestamp>/manifest.json``, which records digest,
size, release asset ID, ``updated_at``, retrieval time, row count and schema digest. A run
whose bytes are unchanged still writes a receipt (it is a later observation) but no new object.

Policy, from ADR-0048 and the #216 capture plan:

* Requests go only to GitHub hosts. NBA hosts are refused here, including on redirect.
* A falling row count, a size change or a schema change is **recorded as a flag**, not an abort.
  An HTTP failure is recorded as a gap in the receipt and is never back-filled.
* Nothing is overwritten. An existing object with different bytes is a hard error.

This module deliberately needs only the standard library and DuckDB so that the scheduled job
can run from a small runtime copy. Roster-census logic lives in ``bil.data.roster_census``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

import duckdb

VERSION = "mirror-capture-issue-256-v1"
ATTRIBUTION = "NBA.com"
SDV_REPO = "sportsdataverse/sportsdataverse-data"
SDV_API = f"https://api.github.com/repos/{SDV_REPO}/releases/tags"
SDV_DOWNLOAD = f"https://github.com/{SDV_REPO}/releases/download"
SHUF_ROOT_TREE = "https://api.github.com/repos/shufinskiy/nba_data/git/trees/main"
SHUF_TREE = "https://api.github.com/repos/shufinskiy/nba_data/git/trees"
USER_AGENT = "basketball-intelligence-lab-private-research/256 (GitHub mirrors only)"
MIN_INTERVAL_SECONDS = 2.0
ALLOWED_HOSTS = {"github.com", "api.github.com", "raw.githubusercontent.com"}
ALLOWED_SUFFIX = ".githubusercontent.com"
GROUPS = ("tracking", "roster", "shufinskiy")
LEAGUEDASH_EXPANSION = (
    "player_tracking_drives",
    "player_tracking_passing",
    "player_tracking_possessions",
    "player_tracking_catchshoot",
    "player_tracking_pullupshot",
    "player_tracking_efficiency",
    "player_tracking_elbowtouch",
    "player_tracking_painttouch",
    "player_tracking_posttouch",
    "player_bio",
    "player_stats_misc",
    "player_stats_scoring",
    "player_stats_usage",
    "standings",
)
DEFAULT_SEASON_END_YEAR = 2027  # used only as a typed default for helpers; the CLI derives it
STALE_TEMP_AGE = 3600.0


def current_season_end_year(now: datetime) -> int:
    """Season ending year at ``now``: the season rolls over in October (2026-11 -> 2027)."""
    return now.year + 1 if now.month >= 10 else now.year


DEFAULT_TIMEOUT = 60


class CaptureError(RuntimeError):
    """Raised when the store would be corrupted or a receipt cannot be verified."""


@dataclass(frozen=True)
class Target:
    key: str
    group: str
    tag: str
    name: str
    optional: bool = False
    validate: bool = False


def targets(season_end_year: int) -> tuple[Target, ...]:
    y = season_end_year
    return (
        Target("matchups", "tracking", "nba_stats_game_matchups", f"game_matchups_{y}.parquet"),
        Target(
            "hustle",
            "tracking",
            "nba_stats_hustle",
            f"leaguehustlestatsplayer_regular-season_totals_{y}.parquet",
        ),
        Target(
            "hustle_playoffs",
            "tracking",
            "nba_stats_hustle",
            f"leaguehustlestatsplayer_playoffs_totals_{y}.parquet",
            optional=True,
        ),
        Target("rim", "tracking", "nba_stats_leaguedash", f"player_tracking_defense_{y}.parquet"),
        *(
            Target(key, "tracking", "nba_stats_leaguedash", f"{key}_{y}.parquet", validate=True)
            for key in LEAGUEDASH_EXPANSION
        ),
        Target(
            "shot_report",
            "tracking",
            "nba_stats_game_report_shots",
            f"game_report_shots_{y}.parquet",
            optional=True,
        ),
        Target("roster", "roster", "nba_stats_rosters", f"rosters_{y}.parquet"),
    )


# --- HTTP ------------------------------------------------------------------------------------


def host_allowed(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (host in ALLOWED_HOSTS or host.endswith(ALLOWED_SUFFIX))


class _Guard(HTTPRedirectHandler):
    def __init__(self) -> None:
        self.seen: list[str] = []

    def redirect_request(
        self, req: Any, fp: Any, code: Any, msg: Any, headers: Any, newurl: Any
    ) -> Request | None:
        if not host_allowed(newurl):
            raise HTTPError(
                newurl, 403, "redirect to a host outside the GitHub allow-list", headers, fp
            )
        self.seen.append(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    error: str | None = None
    redirects: tuple[str, ...] = ()


Fetcher = Callable[[str], Response]


def http_fetch(url: str) -> Response:
    """GET ``url`` with a descriptive user agent. Never contacts a host outside GitHub."""
    if not host_allowed(url):
        raise CaptureError(f"refusing a request outside the GitHub allow-list: {url}")
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json, application/octet-stream;q=0.9",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    guard = _Guard()
    try:
        with build_opener(guard).open(request, timeout=DEFAULT_TIMEOUT) as response:
            return Response(int(response.status), response.read(), None, tuple(guard.seen))
    except HTTPError as error:
        message = f"HTTP {error.code}: {error.reason}"
        return Response(int(error.code), b"", message, tuple(guard.seen))
    except (URLError, TimeoutError, OSError) as error:
        return Response(0, b"", f"{type(error).__name__}: {error}", tuple(guard.seen))


# --- Store -----------------------------------------------------------------------------------


def sha256_bytes(data: bytes) -> str:
    return sha256(data).hexdigest()


def sha256_path(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def object_relpath(digest: str, extension: str) -> str:
    return f"objects/{digest[:2]}/{digest}.{extension}"


def clean_stale_temporaries(root: Path, now: float | None = None) -> int:
    """Remove ``.tmp-*`` objects and ``.staging-*`` receipts left by a crashed run (over 1 h old)."""
    cutoff = (time.time() if now is None else now) - STALE_TEMP_AGE
    removed = 0
    for pattern, base in ((".tmp-*", root / "objects"), (".staging-*", root / "captures")):
        if not base.is_dir():
            continue
        for path in base.rglob(pattern):
            if path.stat().st_mtime < cutoff:
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink(missing_ok=True)
                removed += 1
    return removed


def store_object(root: Path, data: bytes, extension: str) -> tuple[str, str, bool]:
    """Write ``data`` once, content-addressed. Returns (digest, relative path, newly_written)."""
    digest = sha256_bytes(data)
    relative = object_relpath(digest, extension)
    target = root / relative
    if target.exists():
        if target.stat().st_size != len(data) or sha256_path(target) != digest:
            raise CaptureError(f"stored object differs from its content address: {relative}")
        return digest, relative, False
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".tmp-{os.getpid()}-{digest}")
    temporary.unlink(missing_ok=True)
    temporary.write_bytes(data)
    temporary.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    os.replace(temporary, target)
    return digest, relative, True


# --- Receipt model ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MirrorAsset:
    key: str
    kind: str  # release_inventory | release_asset | git_tree
    path: str
    sha256: str
    size_bytes: int
    retrieved_at: datetime
    source_url: str
    release_asset_id: int | None = None
    release_updated_at: str | None = None
    release_digest: str | None = None
    rows: int | None = None
    schema_sha256: str | None = None
    columns: tuple[tuple[str, str], ...] | None = None


@dataclass(frozen=True)
class MirrorCapture:
    directory: Path
    manifest_sha256: str
    captured_at: datetime
    season_end_year: int
    groups: tuple[str, ...]
    assets: tuple[MirrorAsset, ...]
    flags: tuple[Mapping[str, Any], ...]
    failures: tuple[Mapping[str, Any], ...]

    def asset(self, key: str) -> MirrorAsset | None:
        return next((a for a in self.assets if a.key == key), None)


def _asset_json(asset: MirrorAsset) -> dict[str, Any]:
    return {
        "key": asset.key,
        "kind": asset.kind,
        "path": asset.path,
        "sha256": asset.sha256,
        "size_bytes": asset.size_bytes,
        "retrieved_at": asset.retrieved_at.isoformat(),
        "source_url": asset.source_url,
        "release_asset_id": asset.release_asset_id,
        "release_updated_at": asset.release_updated_at,
        "release_digest": asset.release_digest,
        "rows": asset.rows,
        "schema_sha256": asset.schema_sha256,
        "columns": [list(c) for c in asset.columns] if asset.columns is not None else None,
    }


def _asset_from_json(item: Mapping[str, Any]) -> MirrorAsset:
    retrieved = datetime.fromisoformat(item["retrieved_at"])
    if retrieved.utcoffset() is None:
        raise CaptureError("capture clocks must include a timezone")
    columns = item.get("columns")
    return MirrorAsset(
        key=item["key"],
        kind=item["kind"],
        path=item["path"],
        sha256=item["sha256"],
        size_bytes=item["size_bytes"],
        retrieved_at=retrieved,
        source_url=item["source_url"],
        release_asset_id=item.get("release_asset_id"),
        release_updated_at=item.get("release_updated_at"),
        release_digest=item.get("release_digest"),
        rows=item.get("rows"),
        schema_sha256=item.get("schema_sha256"),
        columns=tuple((c[0], c[1]) for c in columns) if columns is not None else None,
    )


def load_mirror_capture(root: Path, name: str) -> MirrorCapture:
    """Verify a receipt: every object must exist and match its recorded size and SHA-256."""
    directory = root / "captures" / name
    raw = (directory / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    if (
        manifest.get("schema_version") != 1
        or manifest.get("attribution") != ATTRIBUTION
        or manifest.get("version") != VERSION
    ):
        raise CaptureError("mirror capture manifest schema, version or attribution mismatch")
    resolved_root = (root / "objects").resolve()
    assets = []
    for item in manifest["assets"]:
        asset = _asset_from_json(item)
        path = (root / asset.path).resolve()
        if not path.is_relative_to(resolved_root):
            raise CaptureError("capture asset path escapes the object store")
        if not path.is_file():
            raise CaptureError(f"capture asset is missing: {asset.path}")
        if path.stat().st_size != asset.size_bytes or sha256_path(path) != asset.sha256:
            raise CaptureError(f"asset bytes differ from the receipt: {asset.path}")
        if asset.sha256 not in asset.path:
            raise CaptureError("asset path is not content-addressed")
        assets.append(asset)
    return MirrorCapture(
        directory=directory,
        manifest_sha256=sha256_bytes(raw),
        captured_at=datetime.fromisoformat(manifest["captured_at"]),
        season_end_year=manifest["season_end_year"],
        groups=tuple(manifest["groups"]),
        assets=tuple(assets),
        flags=tuple(manifest["flags"]),
        failures=tuple(manifest["failures"]),
    )


def list_captures(root: Path) -> list[str]:
    base = root / "captures"
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir() if p.is_dir() and not p.name.startswith("."))


# --- Content inspection (metadata only) ------------------------------------------------------


def inspect_parquet(
    path: Path, *, scan: bool = False
) -> tuple[int | None, tuple[tuple[str, str], ...] | None]:
    """Return row count and schema, optionally validating data pages."""
    try:
        with duckdb.connect() as connection:
            rows = connection.execute(
                "SELECT num_rows FROM parquet_file_metadata(?)", [str(path)]
            ).fetchone()
            described = connection.execute(
                "DESCRIBE SELECT * FROM read_parquet(?)", [str(path)]
            ).fetchall()
            if scan:
                connection.execute(
                    "SELECT bit_xor(hash(COLUMNS(*))) FROM read_parquet(?)", [str(path)]
                ).fetchall()
    except duckdb.Error:
        return None, None
    return (int(rows[0]) if rows else None), tuple((str(r[0]), str(r[1])) for r in described)


def schema_digest(columns: Sequence[tuple[str, str]]) -> str:
    return sha256_bytes(json.dumps([list(c) for c in columns]).encode())


def inspect_json(data: bytes, kind: str) -> int | None:
    """Entry count: release assets or tree entries."""
    try:
        parsed = json.loads(data)
    except ValueError:
        return None
    if kind == "release_inventory" and isinstance(parsed, dict):
        return len(parsed.get("assets", []))
    if kind == "git_tree" and isinstance(parsed, dict):
        return len(parsed.get("tree", []))
    return None


# --- Flags -----------------------------------------------------------------------------------


def previous_assets(root: Path, season_end_year: int) -> tuple[dict[str, MirrorAsset], list[str]]:
    """Newest earlier asset per key, from receipts of the same season (manifests only).

    Groups run on different cadences, so each key is compared with the last receipt that
    held *that key*, not with the last receipt overall. Bytes are not re-hashed here:
    ``load_mirror_capture`` does that when a receipt is used.
    """
    found: dict[str, MirrorAsset] = {}
    problems: list[str] = []
    for name in reversed(list_captures(root)):
        try:
            manifest = json.loads((root / "captures" / name / "manifest.json").read_bytes())
            if manifest["season_end_year"] != season_end_year:
                continue
            for item in manifest["assets"]:
                found.setdefault(item["key"], _asset_from_json(item))
        except (OSError, ValueError, KeyError, TypeError, CaptureError) as error:
            problems.append(f"{name}: {error}")
    return found, problems


def compare_with_previous(
    current: Sequence[MirrorAsset],
    previous: Mapping[str, MirrorAsset],
    groups: Sequence[str] = GROUPS,
    season_end_year: int = DEFAULT_SEASON_END_YEAR,
) -> list[dict[str, Any]]:
    """Flag changes against the newest earlier asset per key. Flags never abort a capture."""
    if not previous:
        return [
            {
                "code": "first_capture",
                "severity": "info",
                "key": "*",
                "detail": "no earlier receipt",
            }
        ]
    flags: list[dict[str, Any]] = []
    for asset in current:
        before = previous.get(asset.key)
        if before is None:
            flags.append(
                {"code": "new_asset", "severity": "info", "key": asset.key, "detail": asset.path}
            )
            continue

        def flag(code: str, severity: str, detail: str, key: str = asset.key) -> None:
            flags.append({"code": code, "severity": severity, "key": key, "detail": detail})

        if asset.sha256 == before.sha256:
            flag("bytes_unchanged", "info", "identical to the previous receipt")
        if asset.size_bytes != before.size_bytes:
            flag("size_changed", "info", f"{before.size_bytes} -> {asset.size_bytes} bytes")
            if asset.size_bytes < before.size_bytes:
                flag("size_fell", "warning", f"{before.size_bytes} -> {asset.size_bytes} bytes")
        if asset.rows is not None and before.rows is not None and asset.rows < before.rows:
            flag("row_count_fell", "warning", f"{before.rows} -> {asset.rows} rows")
        if (
            asset.schema_sha256 is not None
            and before.schema_sha256 is not None
            and asset.schema_sha256 != before.schema_sha256
        ):
            old = dict(before.columns or ())
            new = dict(asset.columns or ())
            detail = {
                "added": sorted(set(new) - set(old)),
                "removed": sorted(set(old) - set(new)),
                "retyped": sorted(c for c in set(old) & set(new) if old[c] != new[c]),
            }
            flag("schema_changed", "warning", json.dumps(detail))
        if (
            asset.release_asset_id is not None
            and before.release_asset_id is not None
            and asset.release_asset_id != before.release_asset_id
        ):
            flag(
                "release_asset_replaced",
                "info",
                f"{before.release_asset_id} -> {asset.release_asset_id}",
            )
    for before in previous.values():
        if not any(a.key == before.key for a in current) and _group_of(
            before.key, groups, season_end_year
        ):
            flags.append(
                {
                    "code": "asset_not_captured",
                    "severity": "warning",
                    "key": before.key,
                    "detail": "present in the previous receipt, absent now",
                }
            )
    return flags


# --- Capture ---------------------------------------------------------------------------------


@dataclass
class _Run:
    root: Path
    fetch: Fetcher
    clock: Callable[[], datetime]
    sleep: Callable[[float], None]
    interval: float
    assets: list[MirrorAsset] = field(default_factory=list)
    failures: list[dict[str, Any]] = field(default_factory=list)
    flags: list[dict[str, Any]] = field(default_factory=list)
    requests: int = 0
    _last: float | None = None

    def get(self, url: str, kind: str, key: str) -> Response | None:
        if self._last is not None:
            wait = self.interval - (time.monotonic() - self._last)
            if wait > 0:
                self.sleep(wait)
        started = self.clock()
        response = self.fetch(url)
        self._last = time.monotonic()
        self.requests += 1
        log = self.root / "request-log.tsv"
        new = not log.exists()
        with log.open("a") as handle:
            if new:
                handle.write("utc\thost\tkey\tkind\turl\tstatus\tbytes\n")
            host = urlparse(url).hostname or ""
            handle.write(
                f"{started:%Y-%m-%dT%H:%M:%SZ}\t{host}\t{key}\t{kind}\t{url}\t"
                f"{response.status}\t{len(response.body)}\n"
            )
        if response.redirects:
            redirect_log = self.root / "redirect-log.tsv"
            fresh = not redirect_log.exists()
            with redirect_log.open("a") as handle:
                if fresh:
                    handle.write("utc\tkey\turl\tredirected_to\n")
                for target in response.redirects:
                    handle.write(f"{started:%Y-%m-%dT%H:%M:%SZ}\t{key}\t{url}\t{target}\n")
        if response.status != 200:
            self.failures.append(
                {
                    "key": key,
                    "url": url,
                    "status": response.status,
                    "error": response.error or f"HTTP {response.status}",
                    "at": started.isoformat(),
                }
            )
            return None
        return response

    def keep(
        self,
        response: Response,
        *,
        key: str,
        kind: str,
        url: str,
        extension: str,
        meta: Mapping[str, Any] | None = None,
        parquet_metadata: tuple[int, tuple[tuple[str, str], ...]] | None = None,
    ) -> MirrorAsset:
        retrieved = self.clock()
        digest, relative, _ = store_object(self.root, response.body, extension)
        rows: int | None
        columns: tuple[tuple[str, str], ...] | None = None
        if extension == "parquet":
            rows, columns = parquet_metadata or inspect_parquet(self.root / relative)
            if columns is None:
                self.flags.append(
                    {
                        "code": "unreadable_parquet",
                        "severity": "warning",
                        "key": key,
                        "detail": relative,
                    }
                )
        else:
            rows = inspect_json(response.body, kind)
            if rows is None:
                self.flags.append(
                    {
                        "code": "unparsable_json",
                        "severity": "warning",
                        "key": key,
                        "detail": relative,
                    }
                )
        meta = meta or {}
        asset = MirrorAsset(
            key=key,
            kind=kind,
            path=relative,
            sha256=digest,
            size_bytes=len(response.body),
            retrieved_at=retrieved,
            source_url=url,
            release_asset_id=meta.get("id"),
            release_updated_at=meta.get("updated_at"),
            release_digest=meta.get("digest"),
            rows=rows,
            schema_sha256=schema_digest(columns) if columns else None,
            columns=columns,
        )
        self.assets.append(asset)
        return asset


def _inventory(run: _Run, tag: str) -> dict[str, Mapping[str, Any]] | None:
    url = f"{SDV_API}/{tag}"
    response = run.get(url, "release_inventory", f"inventory:{tag}")
    if response is None:
        return None
    run.keep(response, key=f"inventory:{tag}", kind="release_inventory", url=url, extension="json")
    try:
        listing = json.loads(response.body)["assets"]
        return {item["name"]: item for item in listing}
    except (ValueError, KeyError, TypeError):
        run.failures.append(
            {"key": f"inventory:{tag}", "url": url, "status": 200, "error": "unparsable inventory"}
        )
        return None


def _valid_release_metadata(item: Mapping[str, Any]) -> bool:
    asset_id, size = item.get("id"), item.get("size")
    if type(asset_id) is not int or asset_id <= 0 or type(size) is not int or size <= 0:
        return False
    updated = item.get("updated_at")
    try:
        if not isinstance(updated, str) or datetime.fromisoformat(updated).tzinfo is None:
            return False
    except ValueError:
        return False
    digest = item.get("digest")
    return digest is None or (
        isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is not None
    )


def _capture_release_assets(run: _Run, wanted: Sequence[Target]) -> None:
    inventories: dict[str, dict[str, Mapping[str, Any]] | None] = {}
    for tag in dict.fromkeys(t.tag for t in wanted):
        inventories[tag] = _inventory(run, tag)
    for target in wanted:
        listing = inventories.get(target.tag)
        if listing is None:
            continue  # inventory failure already recorded
        item = listing.get(target.name)
        if item is None:
            if not target.optional:
                run.failures.append(
                    {
                        "key": target.key,
                        "url": f"{SDV_DOWNLOAD}/{target.tag}/{target.name}",
                        "status": 0,
                        "error": "asset absent from the release inventory",
                    }
                )
            continue
        url = f"{SDV_DOWNLOAD}/{target.tag}/{target.name}"
        if target.validate and not _valid_release_metadata(item):
            run.failures.append(
                {
                    "key": target.key,
                    "url": url,
                    "status": 0,
                    "error": "missing release asset metadata",
                }
            )
            continue
        response = run.get(url, "release_asset", target.key)
        if response is None:
            continue
        parquet_metadata = None
        if target.validate:
            published = str(item.get("digest") or "")
            if item["size"] != len(response.body) or (
                published.startswith("sha256:") and published[7:] != sha256_bytes(response.body)
            ):
                run.failures.append(
                    {
                        "key": target.key,
                        "url": url,
                        "status": 200,
                        "error": "release metadata mismatch",
                    }
                )
                continue
            with tempfile.TemporaryDirectory(dir=run.root) as directory:
                path = Path(directory) / target.name
                path.write_bytes(response.body)
                rows, columns = inspect_parquet(path, scan=True)
            if rows is None or not columns:
                run.failures.append(
                    {"key": target.key, "url": url, "status": 200, "error": "unreadable parquet"}
                )
                continue
            parquet_metadata = rows, columns
        asset = run.keep(
            response,
            key=target.key,
            kind="release_asset",
            url=url,
            extension=target.name.rsplit(".", 1)[-1],
            meta=item,
            parquet_metadata=parquet_metadata,
        )
        published = str(item.get("digest") or "")
        if published.startswith("sha256:") and published[7:] != asset.sha256:
            run.flags.append(
                {
                    "code": "release_digest_mismatch",
                    "severity": "warning",
                    "key": target.key,
                    "detail": "the asset was replaced between the inventory and the download, "
                    "or the mirror served different bytes",
                }
            )
        if item.get("size") is not None and item["size"] != asset.size_bytes:
            run.flags.append(
                {
                    "code": "inventory_size_mismatch",
                    "severity": "warning",
                    "key": target.key,
                    "detail": f"inventory {item['size']} bytes, downloaded {asset.size_bytes}",
                }
            )


def _capture_shufinskiy(run: _Run) -> None:
    response = run.get(SHUF_ROOT_TREE, "git_tree", "shufinskiy:root-tree")
    if response is None:
        return
    run.keep(
        response, key="shufinskiy:root-tree", kind="git_tree", url=SHUF_ROOT_TREE, extension="json"
    )
    try:
        entries = json.loads(response.body)["tree"]
        sha = next(e["sha"] for e in entries if e["path"] == "datasets" and e["type"] == "tree")
    except (ValueError, KeyError, TypeError, StopIteration):
        run.failures.append(
            {
                "key": "shufinskiy:datasets-tree",
                "url": SHUF_ROOT_TREE,
                "status": 200,
                "error": "no datasets tree",
            }
        )
        return
    url = f"{SHUF_TREE}/{sha}"
    listing = run.get(url, "git_tree", "shufinskiy:datasets-tree")
    if listing is not None:
        run.keep(
            listing, key="shufinskiy:datasets-tree", kind="git_tree", url=url, extension="json"
        )
        try:
            if json.loads(listing.body).get("truncated"):
                run.flags.append(
                    {
                        "code": "tree_truncated",
                        "severity": "warning",
                        "key": "shufinskiy:datasets-tree",
                        "detail": "GitHub truncated the listing",
                    }
                )
        except ValueError:
            pass


def capture(
    root: Path,
    *,
    groups: Sequence[str] = GROUPS,
    season_end_year: int = DEFAULT_SEASON_END_YEAR,
    fetch: Fetcher = http_fetch,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
    interval: float = MIN_INTERVAL_SECONDS,
) -> dict[str, Any]:
    """Run one capture and publish its receipt. Returns a summary. Never overwrites."""
    unknown = set(groups) - set(GROUPS)
    if unknown:
        raise CaptureError(f"unknown capture groups: {sorted(unknown)}")
    if not root.exists() and not root.parent.is_dir():
        raise CaptureError(f"the store's parent directory is missing (volume unmounted?): {root}")
    root.mkdir(exist_ok=True)
    started = clock().astimezone(UTC)
    clean_stale_temporaries(root)
    name = f"{started:%Y%m%dT%H%M%SZ}-{'+'.join(groups)}-p{os.getpid()}"
    final = root / "captures" / name
    if final.exists():
        raise CaptureError(f"capture {name} already exists; nothing was changed")
    previous, previous_problems = previous_assets(root, season_end_year)
    run = _Run(root, fetch, clock, sleep, interval)
    wanted = [t for t in targets(season_end_year) if t.group in groups and t.group != "shufinskiy"]
    if "tracking" in groups or "roster" in groups:
        _capture_release_assets(run, wanted)
    if "shufinskiy" in groups:
        _capture_shufinskiy(run)
    flags = run.flags + compare_with_previous(run.assets, previous, groups, season_end_year)
    for problem in previous_problems:
        flags.append(
            {
                "code": "previous_receipt_unreadable",
                "severity": "warning",
                "key": "*",
                "detail": problem,
            }
        )
    manifest = {
        "schema_version": 1,
        "version": VERSION,
        "attribution": ATTRIBUTION,
        "evidence_tier": "prospective_capture",
        "use": "private noncommercial research; rows stay under data/ and are never redistributed",
        "issue": 256,
        "captured_at": started.isoformat(),
        "finished_at": clock().astimezone(UTC).isoformat(),
        "season_end_year": season_end_year,
        "groups": list(groups),
        "notes": "retrieved_at is the earliest instant the bytes are known to have been available to this project.",
        "request_count": run.requests,
        "assets": [_asset_json(a) for a in run.assets],
        "flags": flags,
        "failures": run.failures,
    }
    staging = root / "captures" / f".staging-{name}-{os.getpid()}"
    staging.mkdir(parents=True)
    try:
        payload = json.dumps(manifest, indent=2, sort_keys=True).encode()
        (staging / "manifest.json").write_bytes(payload)
        (staging / "manifest.json").chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        os.rename(staging, final)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return {
        "capture": name,
        "manifest_sha256": sha256_bytes(payload),
        "requests": run.requests,
        "assets": {
            a.key: {"sha256": a.sha256, "bytes": a.size_bytes, "rows": a.rows} for a in run.assets
        },
        "flags": flags,
        "failures": run.failures,
    }


def _group_of(key: str, groups: Sequence[str], season_end_year: int) -> bool:
    """Whether a missing-asset flag falls in a group captured by this run."""
    if key.startswith("shufinskiy:"):
        return "shufinskiy" in groups
    if key.startswith("inventory:"):
        tag = key.split(":", 1)[1]
        return any(t.tag == tag and t.group in groups for t in targets(season_end_year))
    group = next((t.group for t in targets(season_end_year) if t.key == key), None)
    return group in groups


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="mirror capture store (private, under data/raw)")
    parser.add_argument(
        "--groups", default=",".join(GROUPS), help="comma list of: " + ", ".join(GROUPS)
    )
    parser.add_argument(
        "--season-end-year",
        type=int,
        default=None,
        help="season ending year (2027 = 2026-27); default derives it from today (October rollover)",
    )
    args = parser.parse_args(argv)
    season = args.season_end_year or current_season_end_year(datetime.now(UTC))
    summary = capture(
        args.root,
        groups=tuple(g for g in args.groups.split(",") if g),
        season_end_year=season,
    )
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 2 if summary["failures"] else 0


if __name__ == "__main__":
    sys.exit(main())
