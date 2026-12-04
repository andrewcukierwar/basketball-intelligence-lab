"""Capture third-party GitHub copies of published LEBRON tables with their git history (#322).

Public repositories redistribute BBall Index LEBRON tables. Their git history turns each commit of
a file into a dated snapshot: the commit time is an upper bound on when those values were published.
This script stores every distinct blob version of each listed file under a private, gitignored
directory, with one receipt per version (repo, path, commit SHA and date, blob SHA, SHA-256). It
then writes a schema-only manifest (column names or counts, row count, season counts), built by
the value-safe helpers in ``lebron_capture_common``, outside the raw directory.

These are secondary sources with weaker provenance than BBall Index itself. Values are never
printed. ADR-0052 forbids reading them before the #318 freeze record. Listing commits uses the
authenticated `gh` CLI.

Usage:
    python scripts/capture_lebron_github.py --out data/raw/external/bball-index/github \\
        --schema-out data/interim/bball-index-schema/github
    python scripts/capture_lebron_github.py --out ... --inventory   # counts only, no downloads
"""

from __future__ import annotations

import argparse
import csv
import http.client
import io
import json
import subprocess
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from lebron_capture_common import (
    atomic_write,
    git_blob_sha,
    safe_columns,
    season_counts,
    sha256_hex,
)

# (repository, file or directory). A directory captures files whose names contain "lebron".
SOURCES = (
    ("gabriel1200/site_Data", "lebron.csv"),
    ("spencerjmac/macfax", "data/nba"),
    ("jeremydumalig/DataBank", "LEBRON21.csv"),
    ("jeremydumalig/DataBank", "LEBRON22.csv"),
    ("COGS108/Group135_WI26", "data/00-raw/lebron_raw"),
    ("giocld/sieve", "data/LEBRON.csv"),
    ("giocld/sieve", "data/LEBRON_2025-26.csv"),
    ("giocld/sieve", "data/lebron-data-2026.csv"),
    ("mathgonzaga/NBADraftModel", "data/raw/lebron.csv"),
    ("zakhij/NBA-Stats", "itp487/LEBRON.csv"),
)


def gh_json(endpoint: str) -> object:
    output = subprocess.run(
        ["gh", "api", "--paginate", "--slurp", endpoint], check=True, capture_output=True, text=True
    ).stdout
    pages = json.loads(output)
    if isinstance(pages, list) and pages and isinstance(pages[0], list):
        return [item for page in pages for item in page]
    return pages[0] if isinstance(pages, list) and len(pages) == 1 else pages


def files_for(repo: str, path: str) -> list[str]:
    listing = gh_json(f"repos/{repo}/contents/{urllib.parse.quote(path)}")
    if isinstance(listing, list):
        return [
            item["path"]
            for item in listing
            if isinstance(item, dict)
            and item.get("type") == "file"
            and "lebron" in item["name"].lower()
            and item["name"].lower().endswith(".csv")
        ]
    return [path]


def commits_for(repo: str, path: str) -> list[tuple[str, str]]:
    query = urllib.parse.urlencode({"path": path, "per_page": 100})
    commits = gh_json(f"repos/{repo}/commits?{query}")
    assert isinstance(commits, list)
    return [(c["sha"], c["commit"]["committer"]["date"]) for c in commits]


def blob_sha(repo: str, path: str, ref: str) -> str | None:
    try:
        meta = gh_json(f"repos/{repo}/contents/{urllib.parse.quote(path)}?ref={ref}")
    except subprocess.CalledProcessError:
        return None  # file deleted at this commit
    return meta.get("sha") if isinstance(meta, dict) else None


def schema(raw: bytes) -> dict[str, object]:
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8", errors="replace"))))
    if not rows:
        return {"rows": 0, "column_count": 0, "rows_by_season": {}}
    header, body = rows[0], rows[1:]
    result: dict[str, object] = {"rows": len(body)}
    columns = safe_columns(header)
    result.update(columns)
    result["rows_by_season"] = season_counts(header, body) if "columns" in columns else {}
    return result


def download(url: str, expected_blob: str, attempts: int = 4) -> bytes:
    """Download raw bytes and verify them against the git blob SHA."""
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=120) as response:
                raw = bytes(response.read())
            if git_blob_sha(raw) == expected_blob:
                return raw
            error: Exception = ValueError(f"blob mismatch for {url}")
        except (OSError, http.client.IncompleteRead) as caught:
            error = caught
        if attempt == attempts - 1:
            raise error
        time.sleep(5 * (attempt + 1))
    raise AssertionError("unreachable")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--schema-out", type=Path)
    parser.add_argument("--inventory", action="store_true", help="count commits only")
    args = parser.parse_args()
    manifest: list[dict[str, object]] = []
    for repo, root in SOURCES:
        for path in files_for(repo, root):
            commits = commits_for(repo, path)
            if args.inventory:
                span = f"{commits[-1][1]} .. {commits[0][1]}" if commits else "none"
                print(f"{repo} {path}: {len(commits)} commits, {span}")
                continue
            folder = args.out / repo.replace("/", "__") / path.replace("/", "__")
            versions: set[str] = set()
            for sha, date in reversed(commits):
                receipt_path = folder / f"commit_{date[:10]}_{sha[:12]}.receipt.json"
                receipt: dict[str, object] | None = None
                if receipt_path.exists():
                    stored = json.loads(receipt_path.read_text())
                    target = folder / str(stored["file"])
                    if target.exists() and sha256_hex(target.read_bytes()) == stored["sha256"]:
                        receipt = stored
                if receipt is None:
                    blob = blob_sha(repo, path, sha)
                    if blob is None:
                        continue
                    target = folder / f"blob_{blob}.csv"
                    if not (target.exists() and git_blob_sha(target.read_bytes()) == blob):
                        quoted = urllib.parse.quote(path)
                        raw_url = f"https://raw.githubusercontent.com/{repo}/{sha}/{quoted}"
                        atomic_write(target, download(raw_url, blob))
                        time.sleep(0.3)
                    raw = target.read_bytes()
                    receipt = {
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
                file = folder / str(receipt["file"])
                versions.add(str(receipt["blob_sha"]))
                manifest.append({**receipt, **schema(file.read_bytes())})
            print(f"{repo} {path}: {len(commits)} commits, {len(versions)} distinct versions")
    if not args.inventory:
        if args.schema_out is None:
            parser.error("--schema-out is required unless --inventory is given")
        payload = (json.dumps(manifest, indent=2) + "\n").encode()
        atomic_write(args.schema_out / "manifest.json", payload)


if __name__ == "__main__":
    main()
