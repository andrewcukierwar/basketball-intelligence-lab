"""Pinned SportsDataverse NBA draft-history capture and leak-free reader (#413).

Captures and verifies annual ``draft_{season_end_year}.parquet`` assets from the
ADR-0051 authorized open GitHub mirror ``sportsdataverse/sportsdataverse-data``
(release tag ``nba_stats_draft``, covering the 1996–2025 NBA Drafts via
``draft_1997.parquet`` through ``draft_2026.parquet``).

Rights & provenance (ADR-0051):
    - Repository: https://github.com/sportsdataverse/sportsdataverse-data
    - Release tag: ``nba_stats_draft``
    - Repository license: MIT / CC BY 4.0 (underlying NBA.com data treated as
      private noncommercial research with attribution; zero redistribution).
    - No NBA.com scraping and no signed-in / Kaggle access.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import tempfile
import time
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

import duckdb

DraftStatus = Literal["lottery", "later_pick", "undrafted", "missing"]

RELEASE_API_URL = "https://api.github.com/repos/sportsdataverse/sportsdataverse-data/releases/tags/nba_stats_draft"
DEFAULT_DRAFT_DIR = Path("raw/nba-draft-2026-12-07")
FIRST_SEASON_END_YEAR = 1997  # 1996 NBA Draft
LAST_SEASON_END_YEAR = 2026  # 2025 NBA Draft
FIRST_DRAFT_YEAR = FIRST_SEASON_END_YEAR - 1
LAST_DRAFT_YEAR = LAST_SEASON_END_YEAR - 1

RIGHTS_NOTE = (
    "ADR-0051 open GitHub mirror (sportsdataverse/sportsdataverse-data, release "
    "nba_stats_draft). Repository license MIT / CC BY 4.0; underlying NBA Stats "
    "draft data used for private noncommercial research with attribution and zero "
    "redistribution. No NBA.com scraping or signed-in downloads."
)

# Exact draft dates for COVID-shifted drafts; all other 1996-2025 NBA drafts
# took place in late June, so July 1 of draft_year is a conservative upper bound
# that is strictly on or after draft night and strictly before season tip-off.
_EXACT_DRAFT_DATES: dict[int, date] = {
    2020: date(2020, 11, 18),
    2021: date(2021, 7, 29),
}


@dataclass(frozen=True)
class DraftRecord:
    """One drafted player record from the pinned NBA draft history."""

    player_id: str
    player_name: str
    draft_year: int
    overall_pick: int
    round_number: int | None
    round_pick: int | None
    known_as_of: date


def draft_known_as_of(draft_year: int) -> date:
    """Return the leak-free ``known_as_of`` date for a given NBA draft year."""
    if draft_year in _EXACT_DRAFT_DATES:
        return _EXACT_DRAFT_DATES[draft_year]
    return date(draft_year, 7, 1)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


ALLOWED_HOSTS = frozenset(
    {
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)


def _validate_url(url: str) -> None:
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in ALLOWED_HOSTS:
        raise ValueError(f"Refusing to fetch disallowed URL: {url}")
    if ".." in parsed.path.split("/"):
        raise ValueError(f"Refusing to fetch URL with path traversal: {url}")
    if host == "api.github.com" and not parsed.path.startswith(
        "/repos/sportsdataverse/sportsdataverse-data/"
    ):
        raise ValueError(f"Refusing to fetch disallowed API path: {url}")
    if host == "github.com" and not parsed.path.startswith(
        "/sportsdataverse/sportsdataverse-data/"
    ):
        raise ValueError(f"Refusing to fetch disallowed repository path: {url}")


class _AllowListedRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        _validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _http_get(url: str, *, accept: str | None = None, timeout: float = 30.0) -> bytes:
    _validate_url(url)
    headers = {"User-Agent": "basketball-intelligence-lab/draft-history-capture"}
    if accept is not None:
        headers["Accept"] = accept
    req = urllib.request.Request(url, headers=headers)
    opener = urllib.request.build_opener(_AllowListedRedirectHandler())
    with opener.open(req, timeout=timeout) as resp:  # noqa: S310
        return bytes(resp.read())


def _write_immutable(path: Path, data: bytes) -> None:
    if path.exists() or path.is_symlink():
        raise FileExistsError(f"Refusing to overwrite immutable raw asset: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(data)
            tmp_path = Path(tmp.name)
        os.chmod(tmp_path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        os.replace(tmp_path, path)
    except BaseException:
        if tmp_path is not None and tmp_path.exists():
            os.chmod(tmp_path, stat.S_IRUSR | stat.S_IWUSR)
            tmp_path.unlink(missing_ok=True)
        raise


def capture_draft_history(
    out_dir: Path,
    *,
    first_season_end_year: int = FIRST_SEASON_END_YEAR,
    last_season_end_year: int = LAST_SEASON_END_YEAR,
    delay_seconds: float = 0.25,
) -> dict[str, Any]:
    """Capture and pin ``nba_stats_draft`` Parquet assets with SHA-256 receipts."""
    if (out_dir / "manifest.json").exists() or (out_dir / "manifest.json").is_symlink():
        raise FileExistsError(f"Refusing to overwrite existing draft capture: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    retrieved_listing_at = datetime.now(UTC).isoformat()
    listing_bytes = _http_get(RELEASE_API_URL, accept="application/vnd.github+json")
    listing = json.loads(listing_bytes.decode("utf-8"))
    listing_path = out_dir / "release-listing.json"
    _write_immutable(listing_path, listing_bytes)

    assets_by_name = {asset["name"]: asset for asset in listing.get("assets", [])}
    manifest_assets: list[dict[str, Any]] = [
        {
            "kind": "release_listing",
            "path": "release-listing.json",
            "source_url": RELEASE_API_URL,
            "release_updated_at": listing.get("published_at") or listing.get("created_at"),
            "retrieved_at": retrieved_listing_at,
            "season_end_year": None,
            "draft_year": None,
            "size_bytes": len(listing_bytes),
            "sha256": hashlib.sha256(listing_bytes).hexdigest(),
        }
    ]

    with duckdb.connect() as db:
        for end_year in range(first_season_end_year, last_season_end_year + 1):
            filename = f"draft_{end_year}.parquet"
            asset = assets_by_name.get(filename)
            if asset is None:
                raise KeyError(f"Missing expected asset {filename} in nba_stats_draft release")
            url = str(asset["browser_download_url"])
            retrieved_at = datetime.now(UTC).isoformat()
            payload = _http_get(url)
            target = out_dir / filename
            _write_immutable(target, payload)
            row_count = int(
                db.execute(
                    "SELECT COUNT(*) FROM read_parquet(?)",
                    [str(target)],
                ).fetchone()[0]  # type: ignore[index]
            )
            manifest_assets.append(
                {
                    "kind": "draft_release",
                    "path": filename,
                    "source_url": url,
                    "release_updated_at": asset.get("updated_at"),
                    "retrieved_at": retrieved_at,
                    "season_end_year": end_year,
                    "draft_year": end_year - 1,
                    "row_count": row_count,
                    "size_bytes": len(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
            )
            if delay_seconds > 0:
                time.sleep(delay_seconds)

    manifest = {
        "schema_version": "nba-draft-history-v1",
        "issue": "#413",
        "source_repo": "sportsdataverse/sportsdataverse-data",
        "release_tag": "nba_stats_draft",
        "first_season_end_year": first_season_end_year,
        "last_season_end_year": last_season_end_year,
        "first_draft_year": first_season_end_year - 1,
        "last_draft_year": last_season_end_year - 1,
        "rights_note": RIGHTS_NOTE,
        "assets": manifest_assets,
    }
    manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _write_immutable(out_dir / "manifest.json", manifest_bytes)
    return manifest


def _resolve_contained_file(draft_dir: Path, rel: str) -> Path:
    root_resolved = draft_dir.resolve()
    asset_path = (draft_dir / rel).resolve()
    if not asset_path.is_relative_to(root_resolved):
        raise ValueError(f"Manifest path escapes draft directory: {rel}")
    if not asset_path.exists() or not asset_path.is_file():
        raise FileNotFoundError(f"Pinned draft asset missing: {asset_path}")
    return asset_path


def verify_manifest(draft_dir: Path) -> dict[str, str]:
    """Verify every asset in ``manifest.json`` against its pinned SHA-256 digest."""
    manifest_path = draft_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Draft manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    digests: dict[str, str] = {str(manifest_path): _sha256_file(manifest_path)}
    seen_paths: set[str] = set()
    for entry in manifest.get("assets", []):
        rel = entry["path"]
        if rel in seen_paths:
            raise ValueError(f"Duplicate asset path in manifest: {rel}")
        seen_paths.add(rel)
        expected = entry["sha256"]
        asset_path = _resolve_contained_file(draft_dir, rel)
        actual = _sha256_file(asset_path)
        if actual != expected:
            raise ValueError(
                f"SHA-256 mismatch for {asset_path}: expected {expected}, got {actual}"
            )
        digests[str(draft_dir / rel)] = actual
    return digests


def draft_coverage_years(draft_dir: Path) -> tuple[int, int]:
    """Return ``(first_draft_year, last_draft_year)`` covered by ``manifest.json``."""
    manifest = json.loads((draft_dir / "manifest.json").read_text(encoding="utf-8"))
    if "first_draft_year" in manifest and "last_draft_year" in manifest:
        return int(manifest["first_draft_year"]), int(manifest["last_draft_year"])
    years = [
        int(e["draft_year"])
        for e in manifest.get("assets", [])
        if e.get("kind") == "draft_release" and e.get("draft_year") is not None
    ]
    if not years:
        raise ValueError(f"No draft_release years listed in {draft_dir / 'manifest.json'}")
    return min(years), max(years)


def load_draft_history(
    draft_dir: Path,
    *,
    verify: bool = True,
    digests: dict[str, str] | None = None,
) -> dict[str, DraftRecord]:
    """Load pinned draft records keyed by NBA ``player_id`` string.

    When ``verify`` is True, verifies all SHA-256 receipts in ``manifest.json``
    before reading any Parquet asset. If ``digests`` is supplied, records the
    verified file paths and SHA-256 hashes into it.
    """
    if verify:
        verified = verify_manifest(draft_dir)
        if digests is not None:
            digests.update(verified)

    manifest = json.loads((draft_dir / "manifest.json").read_text(encoding="utf-8"))
    draft_entries = sorted(
        (e for e in manifest.get("assets", []) if e.get("kind") == "draft_release"),
        key=lambda e: int(e["season_end_year"]),
    )
    if not draft_entries:
        raise ValueError(f"No draft_release assets listed in {draft_dir / 'manifest.json'}")

    records: dict[str, DraftRecord] = {}
    with duckdb.connect() as db:
        for entry in draft_entries:
            end_year = int(entry["season_end_year"])
            expected_draft_year = end_year - 1
            path = _resolve_contained_file(draft_dir, entry["path"])
            rows = db.execute(
                """
                SELECT person_id, player_name, season, round_number, round_pick, overall_pick
                FROM read_parquet(?)
                WHERE person_id IS NOT NULL AND overall_pick IS NOT NULL
                ORDER BY overall_pick, person_id
                """,
                [str(path)],
            ).fetchall()
            for person_id, player_name, season, round_number, round_pick, overall_pick in rows:
                if int(season) != end_year:
                    raise ValueError(
                        f"Unexpected season {season} in {path.name} (expected {end_year})"
                    )
                pick = int(overall_pick)
                if pick <= 0:
                    continue
                pid = str(int(person_id))
                rec = DraftRecord(
                    player_id=pid,
                    player_name=str(player_name or ""),
                    draft_year=expected_draft_year,
                    overall_pick=pick,
                    round_number=int(round_number) if round_number is not None else None,
                    round_pick=int(round_pick) if round_pick is not None else None,
                    known_as_of=draft_known_as_of(expected_draft_year),
                )
                # Keep the earliest draft record if a player_id ever appears twice.
                records.setdefault(pid, rec)
    return records


def classify_draft_slot(
    player_id: str,
    *,
    debut_season: int,
    debut_date: date,
    first_career_season: int,
    draft_records: Mapping[str, DraftRecord],
    min_covered_draft_year: int = FIRST_DRAFT_YEAR,
    max_covered_draft_year: int = LAST_DRAFT_YEAR,
) -> tuple[int | None, int | None, DraftStatus]:
    """Classify a player's draft year, overall pick, and leak-free ``DraftStatus``.

    Leak-free rules:
      1. A draft record is accepted only if ``record.draft_year <= debut_season``
         and ``record.known_as_of <= debut_date``.
      2. A player absent from ``draft_records`` is marked ``"undrafted"`` only if
         ``min_covered_draft_year <= first_career_season <= max_covered_draft_year``
         and ``debut_date >= draft_known_as_of(first_career_season)``. Players
         outside the pinned draft window (pre-1996 veterans or post-2025 rookies
         before their draft is pinned) remain ``"missing"``.
    """
    rec = draft_records.get(player_id)
    if rec is not None:
        if rec.draft_year <= debut_season and rec.known_as_of <= debut_date:
            status: DraftStatus = "lottery" if rec.overall_pick <= 14 else "later_pick"
            return rec.draft_year, rec.overall_pick, status
        return None, None, "missing"
    if (
        min_covered_draft_year <= first_career_season <= max_covered_draft_year
        and debut_date >= draft_known_as_of(first_career_season)
    ):
        return None, None, "undrafted"
    return None, None, "missing"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    cap = sub.add_parser("capture", help="Capture and pin nba_stats_draft Parquet files")
    cap.add_argument("--out", type=Path, required=True, help="Output directory under data/raw/")
    cap.add_argument("--first-end-year", type=int, default=FIRST_SEASON_END_YEAR)
    cap.add_argument("--last-end-year", type=int, default=LAST_SEASON_END_YEAR)
    cap.add_argument("--delay", type=float, default=0.25)

    ver = sub.add_parser("verify", help="Verify manifest SHA-256 receipts and summarize records")
    ver.add_argument("--dir", type=Path, required=True, help="Pinned draft directory")

    args = parser.parse_args(argv)
    if args.command == "capture":
        manifest = capture_draft_history(
            args.out,
            first_season_end_year=args.first_end_year,
            last_season_end_year=args.last_end_year,
            delay_seconds=args.delay,
        )
        draft_assets = [a for a in manifest["assets"] if a["kind"] == "draft_release"]
        total_rows = sum(int(a["row_count"]) for a in draft_assets)
        print(f"Captured {len(draft_assets)} draft files ({total_rows} rows) into {args.out}")
        return 0

    digests = verify_manifest(args.dir)
    records = load_draft_history(args.dir, verify=False)
    print(f"Verified {len(digests)} files; loaded {len(records)} unique drafted players.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
