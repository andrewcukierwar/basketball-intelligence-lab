"""Capture archived published PIPM tables for post-freeze agreement diagnostics (ADR-0054, #333).

PIPM (Jacob Goldstein, hosted by BBall Index) left public hosting in late 2020. This script stores
the archived copies found by the #333 audit, by the two agent routes ADR-0052 established for
LEBRON and the 2026-12-06 amendment of ADR-0054 extends to PIPM:

- ``wayback``: every distinct HTTP-200 Internet Archive snapshot (``id_`` mode) of the listed
  BBall Index PIPM pages and of the public Google Sheet the 2018 page linked as the PIPM table.
- ``github``: every distinct blob version of public third-party GitHub copies, with commit
  receipts. A commit time is an upper bound on publication time. These copies are a secondary
  provenance tier, and a repository's license cannot grant rights to BBall Index data.

Raw files and per-snapshot receipts go under ``--out`` (``data/raw/external/pipm``, gitignored).
A schema-only manifest (column names or counts, row and season counts, receipts, provenance tier)
goes under ``--schema-out`` (``data/interim/pipm-schema``). Schemas come from the value-safe
helpers in ``lebron_capture_common``, so no rating value is printed or written outside ``--out``.
The live site is not requested. Re-runs resume from verified receipts.

Usage:
    python scripts/capture_pipm_archive.py --out data/raw/external/pipm \\
        --schema-out data/interim/pipm-schema
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.parse
from datetime import UTC, datetime
from pathlib import Path

import capture_lebron_github as github
import capture_lebron_wayback as wayback
from lebron_capture_common import atomic_write, git_blob_sha, sha256_hex, wayback_digest

TIER_PRIMARY = "primary: Internet Archive snapshot of a BBall Index/Goldstein-hosted page"
TIER_SECONDARY = "secondary: third-party GitHub copy; commit time bounds publication time"

# (label, archived URL, CDX match type). "exact" ignores scheme, port and "www."; "prefix" also
# takes query-string variants such as "?usp=sharing". The sheets are the 2018 /player-impact-plus-
# minus/ page's link and the four Google Sheets the Nylon Calculus introduction (S5) linked.
SHEET = "docs.google.com/spreadsheets/d/{}/edit"
WAYBACK_PAGES = (
    ("bball-index-pipm", "bball-index.com/pipm/", "exact"),
    ("bball-index-player-impact-plus-minus", "bball-index.com/player-impact-plus-minus/", "exact"),
    (
        "goldstein-pipm-sheet",
        SHEET.format("1iiDqGlkcIa_0nnMsxsxEdOPmGSqKQgMX7BjAhpiC51g"),
        "prefix",
    ),
    ("nylon-sheet-1", SHEET.format("1l-5R5maQQjjU5Pm7UOsfrvvgI0tc6803n7gc2p-3EQM"), "prefix"),
    ("nylon-sheet-2", SHEET.format("1l6PWeds4w99_z1aQ5sxrwwjyTST_-esvRbQxAQHbsyE"), "prefix"),
    ("nylon-sheet-3", SHEET.format("1qywrSHC38WGLRW5ECFOASd3r-BWrwQP75yKlVi0mc0I"), "prefix"),
    ("nylon-sheet-4", SHEET.format("1wNsTQq-qdLxyJ424gJBmncQFtVu09ylDTDfvFZK9mn4"), "prefix"),
)
# (repository, path). The Pudding's input table: player-seasons 1973-74 to 2017-18.
GITHUB_FILES = (("the-pudding/nba-player-data", "input/pipm.csv"),)


def wayback_snapshots(url: str, match: str = "exact") -> list[tuple[str, str, str]]:
    query = urllib.parse.urlencode(
        {
            "url": url,
            "matchType": match,
            "filter": "statuscode:200",
            "collapse": "digest",
            "fl": "timestamp,digest,original",
        }
    )
    raw, _ = wayback.fetch(f"{wayback.CDX}?{query}")
    rows = (line.split() for line in raw.decode().split("\n"))
    # Sorted so the "-dup" stems below are stable across runs (prefix CDX order is not).
    return sorted((row[0], row[1], row[2]) for row in rows if len(row) == 3)


def verified(receipt_path: Path, folder: Path) -> dict[str, object] | None:
    """A stored receipt whose file still matches its SHA-256, else None."""
    try:
        stored: dict[str, object] = json.loads(receipt_path.read_text())
        target = folder / str(stored["file"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if stored.get("final_url", stored.get("source_url")) != stored.get("source_url"):
        return None  # a redirected snapshot is another capture's content
    if target.exists() and sha256_hex(target.read_bytes()) == stored.get("sha256"):
        return stored
    return None


def capture_wayback(out: Path, unavailable: list[str]) -> list[dict[str, object]]:
    manifest: list[dict[str, object]] = []
    for label, url, match in WAYBACK_PAGES:
        try:
            found = wayback_snapshots(url, match)
        except wayback.Unavailable as error:
            unavailable.append(f"cdx {label}: {error}")
            continue
        time.sleep(wayback.DELAY_SECONDS)
        folder = out / "wayback" / label
        seen: set[str] = set()
        for timestamp, digest, original in found:
            stem = timestamp
            while stem in seen:  # prefix matches can share a timestamp across URL variants
                stem += "-dup"
            seen.add(stem)
            receipt_path = folder / f"{stem}.receipt.json"
            receipt = verified(receipt_path, folder)
            if receipt is None:
                source = f"https://web.archive.org/web/{timestamp}id_/{original}"
                try:
                    raw, final_url = wayback.fetch(source)
                except wayback.Unavailable as error:
                    unavailable.append(str(error))
                    continue
                time.sleep(wayback.DELAY_SECONDS)
                if final_url != source:
                    # The archive served a different capture; storing it under this timestamp
                    # would misdate it. That capture is listed under its own timestamp.
                    unavailable.append(f"redirected {source} -> {final_url}")
                    continue
                target = folder / f"{stem}.html"
                atomic_write(target, raw)
                receipt = {
                    "route": "wayback",
                    "provenance_tier": TIER_PRIMARY,
                    "page": label,
                    "wayback_timestamp": timestamp,
                    "cdx_digest": digest,
                    "digest_match": wayback_digest(raw) == digest,
                    "source_url": source,
                    "final_url": final_url,
                    "file": target.name,
                    "bytes": len(raw),
                    "sha256": sha256_hex(raw),
                    "retrieved_at_utc": datetime.now(UTC).isoformat(),
                }
                atomic_write(receipt_path, (json.dumps(receipt, indent=2) + "\n").encode())
            raw = (folder / str(receipt["file"])).read_bytes()
            manifest.append({**receipt, **wayback.schema(raw)})
        print(f"wayback {label}: {len(found)} distinct snapshots")
    return manifest


def capture_github(out: Path) -> list[dict[str, object]]:
    manifest: list[dict[str, object]] = []
    for repo, path in GITHUB_FILES:
        commits = github.commits_for(repo, path)
        folder = out / "github" / repo.replace("/", "__") / path.replace("/", "__")
        for sha, date in reversed(commits):
            receipt_path = folder / f"commit_{date[:10]}_{sha[:12]}.receipt.json"
            receipt = verified(receipt_path, folder)
            if receipt is None:
                blob = github.blob_sha(repo, path, sha)
                if blob is None:
                    continue  # file deleted at this commit
                target = folder / f"blob_{blob}.csv"
                if not (target.exists() and git_blob_sha(target.read_bytes()) == blob):
                    quoted = urllib.parse.quote(path)
                    raw_url = f"https://raw.githubusercontent.com/{repo}/{sha}/{quoted}"
                    atomic_write(target, github.download(raw_url, blob))
                    time.sleep(0.3)
                raw = target.read_bytes()
                receipt = {
                    "route": "github",
                    "provenance_tier": TIER_SECONDARY,
                    "repo": repo,
                    "path": path,
                    "commit_sha": sha,
                    "commit_date_utc": date,
                    "blob_sha": blob,
                    "file": target.name,
                    "bytes": len(raw),
                    "sha256": sha256_hex(raw),
                    "retrieved_at_utc": datetime.now(UTC).isoformat(),
                }
                atomic_write(receipt_path, (json.dumps(receipt, indent=2) + "\n").encode())
            raw = (folder / str(receipt["file"])).read_bytes()
            manifest.append({**receipt, **github.schema(raw)})
        print(f"github {repo} {path}: {len(commits)} commits")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--schema-out", type=Path, required=True)
    parser.add_argument("--route", choices=("all", "wayback", "github"), default="all")
    args = parser.parse_args()
    unavailable: list[str] = []
    snapshots: list[dict[str, object]] = []
    if args.route in ("all", "github"):
        snapshots += capture_github(args.out)
    if args.route in ("all", "wayback"):
        snapshots += capture_wayback(args.out, unavailable)
    summary = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "attribution": "PIPM by Jacob Goldstein, published by BBall Index and Nylon Calculus",
        "snapshots": snapshots,
        "unavailable": unavailable,
    }
    name = "manifest.json" if args.route == "all" else f"manifest-{args.route}.json"
    atomic_write(args.schema_out / name, (json.dumps(summary, indent=2) + "\n").encode())
    print(f"{len(snapshots)} snapshots, {len(unavailable)} unavailable")


if __name__ == "__main__":
    main()
